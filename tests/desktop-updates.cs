using System;
using System.Security.Cryptography;
using System.Text;
class UpdateTests {
    static void Main() {
        using(var rsa=new RSACryptoServiceProvider(3072))
        using(var hash=SHA256.Create()) {
            rsa.PersistKeyInCsp=false;
            var data=new byte[]{10,20,30};
            string key=rsa.ToXmlString(false);
            string signed="99.0.0.0 "+BitConverter.ToString(hash.ComputeHash(data)).Replace("-","");
            string manifest=signed+" "+Convert.ToBase64String(rsa.SignData(Encoding.UTF8.GetBytes(signed),"SHA256"));
            if(!Updates.Verify(manifest,data,key) || Updates.Verify(manifest.Replace("99.","98."),data,key) ||
                Updates.Verify(manifest.Replace("99.","0."),data,key) || Updates.Verify("invalid",data,key))
                throw new Exception("Signature or version test failed");
            data[0]++;
            if(Updates.Verify(manifest,data,key)) throw new Exception("Altered installer accepted");
            Console.WriteLine("Update verification passed");
        }
    }
}
